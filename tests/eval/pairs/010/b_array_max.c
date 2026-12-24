int array_max(int a[], int n)
{
  int m;
  int i;
  if (0 >= n)
    return 0;
  m = a[0];
  for (i = 1; n > i; i++)
  {
    if (m < a[i])
      m = a[i];
  }

  return m;
}


