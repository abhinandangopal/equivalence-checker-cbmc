int is_sorted(int a[], int n)
{
  int i;
  {
    i = 0;
    while ((i + 1) < n)
    {
      if (a[i] > a[i + 1])
        return 0;
      i++;
    }

  }
  return 1;
}


