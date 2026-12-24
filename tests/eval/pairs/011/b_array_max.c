int array_max(int a[], int n)
{
  int m;
  int i;
  if (!(n <= 0))
  {
  }
  else
    return 0;
  m = a[0];
  for (i = 1; i < n; i++)
  {
    if (!(a[i] > m))
    {
    }
    else
      m = a[i];
  }

  return m;
}


