int array_max(int a[], int n)
{
  int m;
  int i;
  if (n <= 0)
    return 0;
  m = a[0];
  {
    i = 1;
    while (i < n)
    {
      if (a[i] > m)
        m = a[i];
      i++;
    }

  }
  return m;
}


